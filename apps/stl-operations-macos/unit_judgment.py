"""Personal, local, first reading of an interpretation. No model output or public decision."""
from math import isfinite

from catalog.services.academic_reading import digest,ensure
from catalog.services.retrieval import ordered_review as review
from compilation_status import last
from continuous_desk import pieces
from voice_review import record_first

VERSION="personal-clause-1"
LABELS=("直接依据","限定","例外","反证","修正","举例","背景","无关","无法判断")
GRADES=(*review.GRADES,"暂难判断")
VOICES=review.oc.au.VOICES
STANCES=review.oc.au.STANCES
FIELDS=("id","stamp","checked","grade","voice","stance","speaker","scope","roles","seconds")
PLAN=digest([VERSION,LABELS,GRADES,VOICES,STANCES])


def validate(value,uid,size):
    ensure(type(value) is dict and set(value)==set(FIELDS) and value["id"]==uid
           and value["checked"] is True and type(value["stamp"]) is str and len(value["stamp"])==64,
           "incomplete_reading")
    ensure(type(value["roles"]) is list and len(value["roles"])==size and
           all(r in LABELS for r in value["roles"]),"unknown_role")
    ensure(value["grade"] in GRADES and value["voice"] in VOICES and value["stance"] in STANCES,
           "unknown_option")
    ensure(all(type(value[k]) is int and -1<=value[k]<=size for k in ("speaker","scope")),"invalid_location")
    seconds=value["seconds"]
    ensure(type(seconds) in (int,float) and isfinite(seconds) and 0<seconds<86400,"invalid_seconds")
    return dict(value,plan=PLAN,state="individual",adjudicated=False)


def location(n):
    if n==-1:
        return "暂难判断"
    return f"第 {n} 分句" if n else "未明说"


def first(base,actor,book,title,records,view,query,check):
    for record in records:
        for entry in record["entries"]:
            check()
            unit=entry["unit"]
            ensure(unit["id"] in view.notes and unit["id"] in view.graph.nodes,"withdrawn")
            if query and query not in unit["statement"] and not any(
                    query in "".join(book.verify(ref)) for ref in record["context"]):
                continue
            # Reconstruct all clauses from the signed contiguous passage. Do not send prior roles.
            _,_,parts=review.prepare(book,record,entry,unit["model"])
            uid=digest([PLAN,str(actor),book.snapshot,unit["id"],[v[1]["id"] for v in parts.values()]])
            prior=last(base/("unit-first-"+uid+".jsonl"))
            proof=[]
            for n,ref in enumerate(record["context"],1):
                proof.extend(pieces(book,ref,f"{n} · 原句与上下文"))
            text=["待查机器释义 · "+unit["statement"]]
            if prior:
                ensure(set(FIELDS)<=prior.keys() and
                       prior==validate({k:prior[k] for k in FIELDS},uid,len(parts)),"invalid_personal_record")
                text.extend([f'我的初评 · {prior["grade"]}，{prior["voice"]}，{prior["stance"]}',
                             f'发言位置 · {location(prior["speaker"])}，适用范围 · {location(prior["scope"])}'])
            for n,(_,part,_) in parts.items():
                label=f"分句 {n}"
                if prior:
                    label+=" · "+prior["roles"][int(n)-1]
                proof.extend(pieces(book,part,label))
            form=None if prior else dict(size=len(parts),roles=LABELS,grades=GRADES,voices=VOICES,stances=STANCES)
            yield dict(id=uid,title=title,kind="已记录个人初评" if prior else "原文初评 · 尚未记录",
                       text="\n".join(text),proofs=proof,judgment=form)


def save(base,blocks,value,stamp):
    ensure(len(blocks)==1 and blocks[0]["judgment"] and type(value) is dict and
           value.get("stamp")==stamp,"refresh_reading")
    item=blocks[0]
    uid=item["id"]
    row=validate(value,uid,item["judgment"]["size"])
    record_first(base/("unit-first-"+uid+".jsonl"),row)
