"""Read only exact, rebound marker suggestions on the private whole-book review."""
from hashlib import sha256
from pathlib import Path

from catalog.services.academic_reading import digest,ensure
from catalog.services.research import reading_markers as marks,marker_comparison as comparison,marker_layout as layout
import voice_scope_desk as voices
from blind_review import BASE,last
from context_desk import artifact

JOB = marks.VERSION+"-shelf"
LOG = BASE/(JOB+".status.jsonl")
LABELS = dict(speech="发言措辞",condition="适用条件或例外")
GROUPS = dict(sample="原稿抽查",new_chapter="新增章节",truncated_twice="两次截断")
MISSING = dict(neighbour="只在相邻语境",absent="未逐字找到",duplicate="重复摘录",
               multiple="多处相同原字",layout_difference="空白或版面不同",empty="空白摘录")


def reusable(origin,source,knowledge,receipt,load):
    """Permit only additive reading progress against identical authorized source inputs.

    Per-record checks still require a current authorized volume, all current active unit ids,
    the original request and a fresh byte-exact binding of the answer and every segment.
    """
    if receipt["origin"]["edits"]!=origin["edits"] or receipt["origin"]["preview"]!=origin["preview"]:
        return False
    if source["checkpoint"]==origin["source"]:
        return knowledge["checkpoint"]==origin["knowledge"]
    old = load(origin["source"])
    if old["origin"]!=receipt["origin"] or old["books"].keys()!=receipt["books"].keys():
        return False
    prior = load(origin["knowledge"])
    current = load(knowledge["checkpoint"])
    if (prior["source"]!=origin["source"] or current["source"]!=source["checkpoint"] or
        prior["state"]!="private_only" or current["state"]!="private_only" or prior["code"]!=current["code"]):
        return False
    if any(prior["result"][k]!=current["result"][k] for k in ("version","scope","generation")):
        return False
    before,now = prior["result"]["units"],current["result"]["units"]
    return before.keys()<=now.keys() and all(now[u]==v for u,v in before.items())


def state(source,knowledge,receipt):
    head = last(LOG)
    if not head or head["pending"]:
        return head,None
    report = artifact(head["checkpoint"])
    origin = report["origin"]
    if not reusable(origin,source,knowledge,receipt,artifact):
        return head,None
    ensure(report["job"]==JOB and report["plan"]==head["plan"] and not report["pending"]
           and report["model"]==receipt["origin"]["model"] and origin["edits"]==receipt["origin"]["edits"]
           and origin["preview"]==receipt["origin"]["preview"],"原词抽查待重新核对")
    for module in (marks,marks.origin,marks.rr,marks.book_review):
        p = Path(module.__file__)
        ensure(report["code"][p.name]==sha256(p.read_bytes()).hexdigest(),"原词程序已变化")
    ensure(len(origin["records"])==len(report["bindings"]) and
           {row[1] for row in origin["records"].values()}==report["bindings"].keys(),"incomplete_sample")
    return head,report


def cards(review,records,report,forms,query,check):
    book = review.book
    sample = report["origin"]["records"] if report else {}
    for record in records:
        check()
        rid = record["id"]
        entries = record["entries"]
        if not entries or any(e["unit"]["id"] not in review.entries for e in entries):
            continue
        ids = {e["unit"]["id"]:i for i,e in enumerate(entries,1)}
        lines,evidence = [],[]
        data = None
        group = "仅查原文规则"
        if rid in sample:
            edition,h,tag = sample[rid]
            binding = report["bindings"][h]
            job,_,_ = marks.prepare(book,record)
            ensure(h==job[0] and edition==book.source["edition"] and binding["group"]==tag
                   and job[-1]==binding["limit"],"wrong_origin")
            group = GROUPS[tag]
            if binding["state"]=="complete":
                raw = artifact(h,binding["response"])
                data = marks.bind(book,record,raw)
                ensure(binding["proof"]==data["id"],"withdrawn_marker")
                extra = layout.hints(book,record,raw)
                if extra["hints"]:
                    lines.append(f'有 {len(extra["hints"])} 处汉字间空白不同。另列原页写法，不计作逐字一致。')
                    for i,hit in enumerate(extra["hints"].values(),1):
                        evidence.append((hit["ref"],f'空白待核 {i} · '+LABELS[hit["kind"]]))
                if data["issues"]:
                    lines.append("未绑定　"+"、".join(LABELS[k]+"（"+MISSING[v]+"）" for k,v in data["issues"]))
            else:
                marker = dict(job=JOB,handle=h,limit=job[-1],state="incomplete")
                ensure(binding["state"]=="truncated" and binding["proof"] is None
                       and artifact(binding["response"])==marker,"missing_failure")
                lines.append("模型摘录截断。")
        result = comparison.matching(book,record,forms,data)
        if not result["cues"] and rid not in sample:
            continue
        if not result["cues"]:
            lines.append("未定位到唯一原词，仍需核读正文。")
        for n,m in enumerate(result["cues"].values(),1):
            uses = [f'释义 {ids[uid]} '+("与选段重合" if where=="overlap" else "同句其他位置")
                    for uid,where in m["uses"]]
            origins = []
            for src,category,issues in m["sources"]:
                label = ("模型摘录" if src=="model" else "原文规则"+(" · "+voices.ACTORS[category] if category in voices.ACTORS else ""))
                if "denied" in issues:
                    label += "，发言行为被否定"
                elif issues:
                    label += "，需查上下文"
                origins.append(label)
            label = f'{n} · {LABELS[m["kind"]]} · '+ "、".join(origins)
            lines.append(label+"　"+("、".join(uses) or "在各稿选句之外"))
            evidence.append((m["ref"],label))
        for i,entry in enumerate(entries,1):
            u = entry["unit"]
            lines.extend([f'释义 {i} · '+u["question"],u["statement"]])
        focus = {x["id"] for x in record["coverage"]}
        for r in record["context"]:
            evidence.append((r,"完整原句" if r["id"] in focus else "相邻语境 · 不作依据"))
        if query and not any(query in entry["unit"][k] for entry in entries
                             for k in ("question","statement")) and not any(
                                 query in "".join(book.verify(r)) for r,_ in evidence):
            continue
        yield dict(id=digest([JOB,rid,result["id"]]),kind=group+" · 原词待核",
                   text="\n".join(lines),evidence=evidence)
