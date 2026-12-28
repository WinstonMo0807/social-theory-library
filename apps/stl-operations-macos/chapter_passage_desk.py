"""Optional reading queue. One card per original target, with all source interpretations retained."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re

from catalog.models import SemanticIndexVersion
from catalog.services.academic_reading import digest, ensure
from catalog.services.retrieval import chapter_passages as cp
from blind_review import BASE, last
from context_desk import artifact
from continuous_desk import pieces

LOG=BASE/"chapter-passages.status.jsonl"
COMMAND=re.compile(r"(?:#([0-9]+)\s+)?补查(?:\s+([1-9][0-9]*)(?: @([a-f0-9]{64}))?)?")


def current(head,inputs):
    marker=last(LOG)
    if not marker or not inputs or marker.get("threads")!=head["checkpoint"]:
        return None
    saved=artifact(marker["checkpoint"])
    source=saved["inputs"]
    versions=[sha256(Path(p).read_bytes()).hexdigest()
              for p in (cp.__file__,cp.look.literal.terms.__code__.co_filename)]
    generation=SemanticIndexVersion.discovery_objects.filter(status="active").first()
    if (not generation or source["generation"]!=str(generation.pk) or source["version"]!=cp.VERSION
            or generation.config_snapshot["embedding_artifact"]!=source["model"]
            or source["code"][:2]!=versions or source["lexicon"]!=inputs[2].fingerprint):
        return None
    ensure(marker["state"]==saved["state"]=="private_preview" and marker["threads"]==source["threads"]
           and saved["books"].keys()<=inputs[0]["books"].keys(),"invalid_passage_report")
    return marker,saved


def cards(book,name,thread,atlas,lexicon,root,extra,command,check):
    if extra is None:
        return
    saved=extra[1]
    pointer=saved["books"].get(book.source["edition"],{}).get(str(root))
    if not pointer:
        return
    report=artifact(*pointer)
    ensure(report["model"]==saved["inputs"]["model"],"stale_model")
    graph,proofs=cp.replay(book,thread,atlas,report,lexicon,check)
    links=graph.collection(kind="passage_revisit")
    ensure(len(links)==report["counts"]["candidates"],"incomplete")
    by_target=defaultdict(lambda:defaultdict(list))
    for path in links:
        by_target[path["target"]][path["source_index"]].append(path)
    def position(uid):
        p,=proofs[uid]["segments"]
        return p["page_number"],p["start"],p["end"],uid
    def evidence(uid,role):
        return list(pieces(book,proofs[uid],role))
    ordered=sorted(by_target,key=position)
    for number,target in enumerate(ordered,1):
        check()
        sources=by_target[target]
        paths=[p for group in sources.values() for p in group]
        affected=[thread.rows[j] for j in paths[0]["lines"]]
        tag=f"#{root+1} 补查 {number}"
        intro=f"区间 {affected[0]['run']+1} · 第 {affected[0]['ordinal']+1} 至 {affected[-1]['ordinal']+1} 句"
        risks="另处可能有引述、限定或反例，请核原句。" if any(x["alert"] for x in affected) else ""
        common=[*evidence(affected[0]["heading"],"另处目录"),*evidence(target,"另处窗口")]
        card=digest([cp.VERSION,extra[0]["checkpoint"],thread.seal,target,[p["id"] for p in paths]])
        if not command[2]:
            reasons=[f"{len(sources)} 句出发原文，{len(paths)} 条试验线索。输入 {tag} 查看出处和不同解释。",
                     risks,"向量接近只供补查，未核实两处的学术关系。"]
            yield dict(id=card,passageDetail=tag,title=name,
                       kind=tag+" · "+intro,text="\n".join(filter(None,reasons)),proofs=common)
            continue
        if str(number)!=command[2]:
            continue
        ensure(not command[3] or command[3]==card,"changed_passage")
        for i,group in sorted(sources.items()):
            source=thread.rows[i]
            notes=[intro,risks,"下列各项共用一处出发原文。相近程度不代表对应同一个理论问题。"]
            refs=[*common,*evidence(source["heading"],"出发目录"),*evidence(source["original"],"出发原句")]
            for j,row in enumerate(affected):
                refs.extend(evidence(row["original"],f"另处完整原句 {j+1}"))
            for n,p in enumerate(group,1):
                origin=p["proposal"]
                if origin:
                    claim=graph.nodes[origin]
                    notes.extend([f"{n}. 机器拟问 · "+claim["question"],"待核释义 · "+claim["statement"],
                                  "拟定范围 · "+(claim["scope"] or "未明")])
                else:
                    notes.append(f"{n}. "+("原文含问号" if source["literal_question"] else "初读标作问题"))
                refs.extend(evidence(p["basis"],f"出发依据 {n}"))
            context=dict.fromkeys(uid for p in group for uid in p["source_windows"])
            for j,uid in enumerate(context,1):
                refs.extend(evidence(uid,f"计算相似度所用原文窗口 {j}"))
            kind=f"{tag} · 出发区间 {source['run']+1} 第 {source['ordinal']+1} 句"
            yield dict(id=digest([cp.VERSION,target,[p["id"] for p in group]]),title=name,
                       kind=kind,text="\n".join(filter(None,notes)),proofs=refs)
