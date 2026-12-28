"""Compose one bounded review page from original lines, draft blocks and optional re-readings."""
from collections import Counter,defaultdict

from ..academic_notebook import _text
from ..academic_reading import digest,ensure
from ..academic_wiki import page_link
from . import ordered_review as review

oc=review.oc
VERSION="section-notebook-1"
ROLES=dict(supports="支持",qualifies="限定",exception="例外",illustrates="举例",revises="修正",
           opposes="反对",context="背景",unrelated="无关",uncertain="不确定")


def build(book,plan,atlas,queue,index,records,view,opinions,check,withdrawn=()):
    """Always call after live authorization and oc.replay. Rebuild after withdrawal, never repair in place."""
    off=set(withdrawn)
    ensure(view.editions=={book.source["edition"]:book.source["revision"]},"different_volume")
    if any(book.source.get(k) in off for k in ("edition","asset","revision","rev","work","scope")):
        return None
    lines=oc.progress.rq.reopen(book,plan,atlas,queue,index,queue["model"],check)
    job=queue["runs"][index]
    run=atlas["runs"][index]
    packets={p["input"]:p for p in job["packets"]}
    ensure(lines and len(packets)==len(job["packets"]),"empty_or_repeated")
    parts=[r for r in records if r["source"]["initial"] in packets]
    restored=oc.project(book,parts,off)
    cursor=0
    refs={}
    keys={}
    rows=[]
    used=defaultdict(list)
    counts=Counter(lines=len(lines))
    for part in parts:
        check()
        a,b=part["start"],part["stop"]
        src=part["source"]
        packet=packets[src["initial"]]
        ensure(packet["start"]<=cursor==a<b<=packet["stop"] and
               len(part["coverage"])==b-a,"reading_gap")
        cursor=b
        _,full=oc.cr.context(book,lines,a,b)
        ensure(full==part["context"],"different_context")
        if part["id"] in off or any(src.get(k) in off for k in
                ("input","response","initial","initial_response","retry_of")):
            return None
        counts.update(holds=len(part["holds"]),open_notes=int(bool(part["check"])))
        for number,item in enumerate(part["coverage"],a):
            proof=lines[number].proof
            ensure(proof["id"]==item["id"] and proof["id"] not in refs,"unbound_sentence")
            if proof["id"] in off or any(s["page_id"] in off for s in proof["segments"]):
                return None
            book.verify(proof)
            refs[proof["id"]]=proof
            counts.update(revisit=int(item["state"] in ("待补读","原文异常")))
            rows.append(dict(proof=proof["id"],state=item["state"],uses=[]))
        for entry in part["entries"]:
            initial=entry["unit"]
            uid=initial["id"]
            if uid not in restored.notes or restored.notes[uid] in off:
                continue
            ensure(uid in view.notes and uid not in keys and restored.notes[uid]==view.notes[uid]
                   and all(view.graph.nodes[uid][k]==v for k,v in initial.items()),"missing_note")
            second=opinions.get(uid)
            if second:
                ensure(second["unit"]==uid and second["edition"]==book.source["edition"] and
                       second["state"]=="machine_recheck" and second["model"]==queue["model"] and
                       second["id"]==digest({k:v for k,v in second.items() if k!="id"})
                       and {uid,part["id"]}<=set(second["dependencies"]),"wrong_opinion")
                if second["id"] in off or off.intersection(second["dependencies"]):
                    second=None
            roles={r["ref"]["id"]:r for r in second["rows"]} if second else {}
            changed=[]
            selected=[]
            for p in entry["selected"]:
                ref=p["ref"]
                key=ref["id"]
                ensure(key in restored.proofs and restored.proofs[key]==ref,"lost_proof")
                refs[key]=ref
                if second:
                    ensure(key in roles and roles[key]["previous"]==p["role"],"changed_basis")
                    if p["role"]!=roles[key]["role"]:
                        changed.append(key)
                used[key].append(uid)
                selected.append([key,p["role"],roles[key]["role"] if second else None])
            counts.update(units=1,uses=len(selected),reviewed=int(second is not None),changed=int(bool(changed)))
            additions=[]
            for k,r in roles.items():
                if not r["previous"] and r["role"] in ("qualifies","exception","opposes","revises"):
                    book.verify(r["ref"])
                    refs[k]=r["ref"]
                    additions.append([k,r["role"]])
            counts.update(extra_cautions=len(additions))
            keys[uid]=dict(block=view.notes[uid],selected=selected,extra=additions,
                           second=second["id"] if second else None,changed=changed)
        for i,c in enumerate(part["coverage"],a):
            for uid,role,k in c["uses"]:
                if uid in keys:
                    ensure(any(row[:2]==[k,role] for row in keys[uid]["selected"]),"wrong_role")
                    rows[i]["uses"].append([uid,k,role])
            if not rows[i]["uses"] and c["uses"]:
                rows[i]["state"]="待补读"
                counts.update(revisit=int(c["state"] not in ("待补读","原文异常")))
    ensure(cursor==len(lines),"reading_gap")
    shared={k:v for k,v in used.items() if len(v)>1}
    counts.update(distinct=len(used),shared=len(shared))
    details=dict(protocol=VERSION,state="machine_draft",approval="unreviewed",
                 publication_eligible=False,retrieval_eligible=False,edition=book.source["edition"],
                 snapshot=book.snapshot,route=job["route"],run=index,hazards=sorted(set(run["flags"])),
                 gaps=len(run["gaps"]),empty=len(run["empty"]),blocks=keys,sentences=rows,shared=shared,
                 counts=dict(counts))
    return dict(details,id=digest(details)),refs


def markdown(book,page,view,selected):
    """One explicit selection. Reuse notebook anchors. Only include links between selected notes."""
    info,refs=page
    ensure(info["snapshot"]==book.snapshot and info["state"]=="machine_draft"
           and info["id"]==digest({k:v for k,v in info.items() if k!="id"}),"stale")
    chosen=set(selected)
    ensure(chosen and len(chosen)==len(selected) and chosen<=info["blocks"].keys(),"selection")
    out=["# STL · 片段核读稿","","机器工作稿，发言、依据和目录边界均待复核。以下按原文顺序排列。",""]
    def link(k):
        proof=refs[k]
        ensure(proof["id"]==k,"replaced")
        book.verify(proof)
        return " ".join(f'[{s["page_number"]} 页 {s["start"]}–{s["end"]}]'
                        f'({page_link(dict(proof,segments=[s]))})' for s in proof["segments"])
    order=dict.fromkeys(uid for row in info["sentences"] for uid,k,role in row["uses"] if uid in chosen)
    ensure(order.keys()==chosen,"missing_excerpt")
    for uid in order:
        block=info["blocks"][uid]
        claim=view.graph.nodes[uid]
        ensure(view.notes[uid]==block["block"] and claim["edition"]==info["edition"],"wrong_note")
        out.extend(["## "+_text(claim["question"]),"",
                    "候选释义 · "+_text(claim["statement"])+" ^"+block["block"],"",
                    "拟定范围 · "+_text(claim["scope"] or "未明"),""])
        peers=set()
        for k,first,second in block["selected"]:
            roles=ROLES[first]+" → "+(ROLES[second] if second else "待复读")
            out.append("* "+roles+" "+link(k))
            peers.update(info["shared"].get(k,[]))
        for k,role in block["extra"]:
            out.append("* 复读另提"+ROLES[role]+" "+link(k))
        for other in order:
            if other in peers and other!=uid:
                out.append("* 共用摘录，分别核对 [[#^"+view.notes[other]+"]]")
        out.append("")
    return "\n".join(out)
