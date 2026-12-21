"""Reconstruct only the editor-selected task and public evidence for a single answer."""
import hashlib
import re

from django.core.cache import cache

from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog import intelligent as ai
from catalog.models import IntelligentStep
from . import intelligent_answers as qa, intelligent_scholarship as library
from .intelligent_frame import LABELS,check_facts
from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_review import Changed

ACTIVITY={"compare":"对照过两项","verify":"查找过出处","counter":"查找过反例","search":"检索过论文",
          "answer":"看过模型回答","insert":"选段填入过草稿","undo":"撤销过填入","online":"查过公开资料"}
PURPOSE={"机制":"比较解释机制与适用条件","谱系":"核对学术关系","人物":"整理人物经历","发展":"辨别发展阶段","对读":"编排对读",
         "策划":"拟导语与选材","反例":"检验反例","比较":"比较异同","概念":"界定概念",
         "主题":"确定收录范围","方法":"讨论研究方法","书介":"撰写内容提要","讨论":"解答本次提问"}
REQUIRED=re.compile(r"(?:只|仅|必须|限于|先查|根据|基于|参考).{0,14}(?:论文|学术库|学术文献|期刊|文献库|网络资料|crossref|openalex)",re.I)


def digest(obj):
    return hashlib.sha256(ai.pack(obj)).hexdigest()


def progress(actor,pk):
    from catalog.intelligent_tasks import ensure_access,brief
    step=IntelligentStep.objects.filter(pk=pk,owner=actor).first()
    if not step or step.children.filter(owner=actor).exclude(operation="fork").exists():
        raise Changed()
    ensure_access(actor,step.state)
    info=brief(step)
    pending=info["total"]-info["disputed"]-info["done"]
    return f'所选任务的历史记录：已确认 {info["done"]} 项，待商榷 {info["disputed"]} 项，待处理 {pending} 项。'


def context(data,actor,direction):
    frame=data.get("frame") or {}
    page=qa.PAGE_NAMES.get(data["section"],"管理台")
    tab=qa.TABS.get(frame.get("tab"))
    fields=list(dict.fromkeys(LABELS[r["field"]] for r in frame.get("facts",[])))
    lines=["页面｜"+page+(" · "+tab if tab else "")+"。"+("表单有未保存改动。" if frame.get("dirty") else "")
           +("可见栏位有"+"、".join(fields)+"。" if fields else "")
           +(f'选中 {frame["total"]} 项。' if frame.get("total") else "")]
    if data.get("activity"):
        lines.append("近期｜本标签页"+"、".join(ACTIVITY[item] for item in data["activity"])+"。不代表已保存或已核实。")
    if data.get("checkpoint"):
        lines.append("进度｜"+progress(actor,data["checkpoint"]))
    goal=PURPOSE.get(direction,"解答本次提问")
    if re.fullmatch(r"(?:那|请|再|还有)?(?:证据|原文|出处|依据|页码)(?:呢|吗)?[？?。]*",data["question"]):
        goal="核对上次问题的出处，注明哪些内容还需查原文"
    lines.append("目标｜"+(data.get("objective") or goal))
    return lines


def _wire(base,records,limit):
    lines=base.copy()
    for line in records:
        if len(ai.pack({"task":"answer","lines":lines+[line]}))<=limit:
            lines.append(line)
    return lines


def automatic_terms(data,out,local,query,term,direction,required):
    """Only after the editor asks. Never use a guessed draft title or an arbitrary question as search text."""
    if (data.get("frame") or {}).get("dirty") or data.get("checkpoint") or data.get("objective"):
        return []
    if not required and (out["intent"] in {"dates","works"} or
            not (direction in {"比较","发展","机制","概念","谱系","对读","反例","人物","主题"}
                 or re.search("学术|研究|论文|思想|理论|争议|机制|文献|流派|比较|综述|证据|出处|原文|区别",query))):
        return []
    if re.search(r"(?:我刚|我写|我填|未保存|原稿|内部|不要发|仅在本机|本地核查|不要查|不查外网|关闭联网|先预览|先让我|别发|不发给|别搜|不要搜|只查馆藏|仅用本馆|只用本馆)",query):
        return []
    labels=list(dict.fromkeys(v[3:].split(" · ",1)[0] for v in local if " · " in v))
    known=[v for k,v in library.TERMS.items() if k in query or v.lower() in query.lower()]
    if not labels and (not known or data.get("form_name") or data.get("object")):
        return []
    # A published object has passed public_rows(). Fallbacks are curated names, never a draft field.
    topics=[library.TERMS.get(label,label) for label in labels]
    candidates=topics if len(topics)>1 else list(dict.fromkeys(known)) or topics
    if term and term in candidates:
        candidates=[term]+[t for t in candidates if t!=term]
    return [v for v in dict.fromkeys(candidates) if library.refs.clean_query("subject",v) and not library.BAD.search(v)][:2]


def discovery_seed(data,out,query,local,auto,restricted):
    """Only a public record or a title explicitly named for research can seed other sources."""
    if (restricted or (data.get("frame") or {}).get("dirty") or data.get("checkpoint") or data.get("objective")
            or data.get("form_name") or data.get("selected") or data.get("pair") or data.get("previous")
            or re.search(r"不要|不用|不查|不搜|不联|不发|仅|限定|只|手动|先选|先挑|先列|先确认|让我|我来|本地|本机|私稿|草稿|内部|原稿|未保存|别搜|别发|限于|禁止",query)):
        return
    from .intelligent_discovery_sources import term
    titles=re.findall(r"《([^《》]{2,58})》",query)
    if titles:
        if (len(titles)==1 and term(titles[0]) and not data.get("object") and
                re.search("查|搜|找|书评|编纂|策展|原著|学术|归类|流派|争议|研究",query)):
            return dict(term=titles[0],kind="manual")
        return
    if len(auto)!=1 or not re.search("扩大|广泛|扩展|联网|书评|多找|策展|访谈|讲座|学术贡献|学术争议|理论归属",query):
        return
    subject=out.get("subject") or {}
    if local and subject.get("kind") in {"scholar","work"}:
        title=subject.get("label","")
        if term(title) and len(title)<=58:
            return dict(term=title,kind="scholar" if subject["kind"]=="scholar" else "manual")
    if term(auto[0]) and len(auto[0])<=58:
        return dict(term=auto[0],kind="subject")


def prepare(data,actor,out,original,direction,safe,query,prior):
    """Search and inference are separate requests. Never accept a URL, snippet or source ID as proof."""
    if not data.get("reset_plan"):
        data={**{k:v for k,v in prior.items() if k in {"objective","checkpoint"}},**data}
    brief=context(data,actor,direction)
    goal=data.get("objective","")
    question=original or ["方向｜"+direction]+["问题｜"+query[i:i+48] for i in range(0,len(query),48)]
    local=[v for v in question if v.startswith("依据｜")]
    header=[v for v in question if not v.startswith("依据｜")]+brief
    private=(data.get("keep_local") or not safe(query) or (goal and not safe(goal)) or
             out.get("matches") or check_facts(data) or out["intent"] in {"clarify","page"} or
             any(LOCAL_ONLY.search(r["value"]) or WRITE.search(r["value"]) for r in (data.get("frame") or {}).get("facts",[])))
    if goal and not safe(goal):
        raise ValidationError("目标中请只写可公开的研究问题，不含账号、私稿或操作命令。")
    # A missing local entry may still be studied by an explicit public search.
    allowed=not private and bool(original or (not data.get("form_name") and not out.get("subject") and not data.get("object")))
    request=query+" "+goal
    named=[k for k in library.SOURCES if k in request.casefold()]
    only_web=bool(re.search(r"(?:只|仅)(?:用|查|根据|依据|基于|参考|看|采用|使用)?\s*(?:论文|学术库|期刊|学术文献|crossref|openalex)|不(?:要)?(?:用|纳入|参考)(?:馆藏|本馆)",request,re.I))
    unavailable=bool(re.search(r"(?:仅|只|必须|限定).{0,10}(?:知网|万方|维普|cnki|谷歌学术|google\s*scholar|豆瓣|百度百科)",request,re.I))
    required=bool(prior.get("providers") or REQUIRED.search(request) or named or unavailable or only_web)
    if unavailable:
        allowed=False
    choices=named or prior.get("providers") or list(library.SOURCES)
    term=out.get("term","") if allowed else ""
    suggestion=next((v for k,v in library.TERMS.items() if k in query),library.TERMS.get(term,term))
    auto=automatic_terms(data,out,local,query,prior.get("term",""),direction,required) if allowed else []
    if re.search("先选|先挑|先列|等我确认|先确认|让我选|我来选|我来挑|不要自动|手动选|只列出|只找论文|只检索|只搜论文",request):
        auto=[]
    out["assignment"]={"brief":brief,"term":(auto[0] if auto else prior.get("term") or suggestion) if allowed else "",
                        "automatic":bool(auto),"topics":auto,
                        "allowed":allowed,"required":required,"providers":choices,"restricted":bool(named),
                        "notice":"指定的来源目前只能手工核查，不会自动换库。" if unavailable else "",
                        "objective":goal,"checkpoint":str(data.get("checkpoint",""))}
    if allowed:
        seed=discovery_seed(data,out,query,local,auto,required or only_web or prior)
        if seed:
            out["assignment"]["discovery"]=seed
    mark=digest([out["fingerprint"],str(data.get("checkpoint","")),brief,original,query,
                 str(data.get("object")),str(data.get("selected")),str(data.get("previous")),actor.token_version])
    mark=digest([mark,choices,required,allowed,only_web,auto])
    baseline=digest(["guide-2",mark])
    study=data.get("research")
    token=data.get("source_token")
    if not (study or token):
        lines=_wire(header,local,2320) if allowed and original and not required else []
        # Omitted evidence must not turn a grounded question into an unsupported prompt.
        if (local and len(lines)==len(header)) or len(ai.pack({"task":"answer","lines":lines}))>2320:
            lines=[]
        return lines,baseline
    if not allowed:
        raise PermissionDenied("本题不可联网。请核对当前对象与可公开的检索词。")
    if study:
        if data["fingerprint"]!=baseline:
            raise Changed()
        if named and set(study["providers"])!=set(named):
            raise ValidationError("请只检索本次任务指定的学术库。")
        automatic=study.get("automatic",False)
        if automatic and (not auto or study["term"]!=auto[0] or study["providers"]!=choices):
            raise ValidationError("当前页面或资料库已变化，请重新提问。")
        token,snap=library.search(actor,study["term"],study["providers"],mark,question=request,
                                  extra=auto[1:] if automatic else ())
        selected=library.recommend(snap["papers"],request,direction)
        with_library=bool(automatic and local and not only_web)
    else:
        snap=library.load(actor,token,mark)
        selected=data["papers"]
        with_library=data["library"]
    pick=[p for p in snap["papers"] if p["id"] in selected]
    if len(selected)!=len(pick) or (with_library and not local):
        raise ValidationError("选中的资料已变化，请重新核对。")
    if with_library and only_web:
        raise ValidationError("你要求只按学术资料回答，请关闭本馆对照。")
    scope="对照本馆" if with_library else "仅用论文"
    head=header+["范围｜"+scope,"检索｜"+"、".join(snap["terms"])]
    local_lines=["依据｜本馆 · "+v[3:] for v in local] if with_library else []
    # Leave each selected abstract intact. If the request is too large, drop lower ranked
    # papers while building the automatic set. Never silently drop a manual selection.
    study_lines=head+[library.citation(p) for p in pick]+local_lines
    if study:
        while len(pick)>2 and not library.within_budget(study_lines):
            pick.pop()
            study_lines=head+[library.citation(p) for p in pick]+local_lines
    note=""
    if len(pick)<2:
        note="可用论文不足两篇，暂时无法对照。可以换个检索词。"
    elif len({library.key(p["author"]) for p in pick})<2 or len({library.key(p["venue"]) for p in pick})<2 or len({p["issn"] for p in pick})<2:
        note="材料集中在同一作者或期刊，请再选一个独立来源。"
    elif not library.within_budget(study_lines):
        note="超过单次长度，请少选一篇论文。"
    elif len(snap["terms"])>1 and not all(any(library.matches(t,p["title"]) for p in pick) for t in snap["terms"]):
        note="这次只找到一方的论文，无法据此比较双方。可调整检索范围。"
    out["study"]={**{k:snap[k] for k in ("term","terms","providers","trace","papers")},
                  "automatic":bool(study and study.get("automatic")),"token":token,"selected":[p["id"] for p in pick],"library":with_library,
                  "can_compare":bool(local and not only_web),"note":note}
    # Repeating a search returns a fresh ticket but an unchanged answer can still hit this user's cache.
    fp=digest(["study-3",mark,study_lines,with_library,[(p["doi"],p["license"],p["provider"]) for p in pick]])
    return ([] if note else study_lines),fp


def report(reply,study):
    """Keep raw wording. Citation checks establish traceability, never academic truth."""
    lines=reply["materials"]
    raw=reply["text"]
    body,separator,reason=raw.partition("【判断依据】")
    # Some replies append a substantive section after the public justification.
    if separator and "【" in reason:
        reason,extra=reason.split("【",1)
        body=body.rstrip()+"\n\n【"+extra
    main=body.strip() if separator and body.strip() else raw
    if main.startswith("【回答】"):
        main=main[4:].strip() or raw
    reply.update(body=main,rationale=reason.strip() if separator else "")
    ids=list(dict.fromkeys(int(n) for n in re.findall(r"\[(\d{1,4})\]",raw)))
    selected=[p for p in study["papers"] if p["id"] in study["selected"]] if study else []
    reply["references"]=[{"number":i,"cited":i in ids,"text":line,
                          "paper":selected[i-1] if i<=len(selected) else None}
                         for i,line in enumerate(lines,1)]
    if not study:
        return
    used=[n for n in ids if 1<=n<=len(selected)]
    if len(used)<2:
        reply["warnings"].append("回答没有标出两篇论文的依据，暂时无法交叉核对。")
    if study["library"] and not any(len(selected)<n<=len(lines) for n in ids):
        reply["warnings"].append("回答没有标出本馆材料的编号，请核对原文。")
    if re.search(r"第\s*\d+\s*页|[pP]{1,2}\.\s*\d+",raw):
        reply["warnings"].append("本次没有发送原文页码。请勿据此引用页码。")
    # Check short verbatim anchors against the same numbered record, never a different DOI.
    mismatch=[]
    anchors=[]
    checks=[]
    for number,phrase in re.findall(r"\[(\d{1,4})\]\s*「([^」\n]{2,150})」",reason):
        i=int(number)
        exact=1<=i<=len(selected) and bool(phrase.strip()) and phrase.strip() in selected[i-1]["excerpt"]
        checks.append(dict(number=i,phrase=phrase,exact=exact))
        if not exact:
            mismatch.append(number)
        elif i not in anchors:
            anchors.append(i)
    if mismatch:
        reply["warnings"].append(f"{len(mismatch)} 处引语未能逐字对应。请展开引用核对。")
    if len(anchors)<2 and not mismatch:
        reply["warnings"].append("还没有两处能逐字对应的摘要引语。请对照来源再采用。")
    terms={"路径依赖":"path dependence|path dependency","关键节点":"critical juncture|critical turning point",
           "锁定效应":"lock.in","中介变量":"mediating variable|intervening variable","师承":"student of|mentor",
           "首次提出":"first propos|first introduc","直接原因":"direct cause"}
    missing=[k for k,t in terms.items() if k in main and not re.search(t+"|"+k," ".join(lines),re.I)]
    if missing:
        reply["warnings"].append("下列说法在所选文字中未找到对应表述，不能直接归给作者。"+"、".join(missing))
    if any(len(p.strip())>=35 and not re.search(r"\[\d{1,4}\]",p)
           and not re.search("我的解读|我的理解|下一步|待查|核实|提出问题|假设",p)
           for p in main.split("\n\n")):
        reply["warnings"].append("有正文段落没有标出来源，采用前请逐项核实。")
    if re.search(r"若无.{2,50}(?:无法|就不能|不可能)|只要.{2,50}就一定|决定了|唯一(?:原因|途径)|必然导致",main):
        reply["warnings"].append("文中有较强的因果判断。请核对原文是否排除了其他解释。")
    reply["quotes"]=checks
    reply["anchors"]=anchors
    body_ids={int(n) for n in re.findall(r"\[(\d{1,4})\]",main.partition("【本馆对照】")[0])}
    reply["in_body"]=len(body_ids.intersection(range(1,len(selected)+1)))
    reply["checked"]=len(used)
    reply["provided"]=len(selected)
    reply["scope"]="已发送论文摘要和本馆资料" if study["library"] else "仅发送所选论文摘要"
