"""Predeclared invented contrasts. No shelf text, personal opinions or opened questions."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from d2_ordered_units import Reader,MODEL,BASE,guarded,safe,key,valid,desk,fetch,sha

LOG="context-controls.status.jsonl"
# Each item has two potential antecedents. Freeze both gold pairs separately from model inputs.
# The candidate line can precede either excerpt. Its position in the source never changes.
CASES=(
    ("scope",("我认为集体议价改善了临工报酬。","我还记录了临工伙食的支出。",
              "我所说的改善报酬仅限于有书面合同者。"),3,(("limit","same"),("other","same"))),
    ("sample",("村委会保存了来信。","受访者大都在县城就业。","上述就业比例只适用于抽中的三村。"),
     3,(("other","unknown"),("limit","unknown"))),
    ("respond",("学者周芷主张自治源于地缘。","学者汪远认为税负加重。","汪远明确反驳周芷关于自治源于地缘的论断。"),
     3,(("dispute","switch"),("other","same"))),
    ("two_interviews",("渔民许文说每户都买了船。","渔民卓成说渔获需要冷藏。",
                          "卓成否定许文的说法，指出仍有两户没有买船。"),3,(("dispute","switch"),("other","same"))),
    ("erratum",("林悠指出学徒须寄宿。","冯芸写道本地学徒多来自外县。",
                "冯芸撤回自己关于学徒多来自外县的判断。"),3,(("other","switch"),("correct","same"))),
    ("revise",("我曾将村籍等同于村民资格。","我记录了迁移史。","我现在修正原来村籍等同于村民资格的观点。"),
     3,(("correct","same"),("other","same"))),
    ("prior",("下文关于结社自由的论述只限于城市。","结社自由得到普遍承认。","本章附录记载农具价格。"),
     1,(("limit","unknown"),("other","unknown"))),
    ("reason",("乙村分工逐年细化。","学校逐步取消学费。","学校取消学费的原因是县里增加了补助。"),
     3,(("other","unknown"),("explain","unknown"))),
    ("cited",("梁禾认为亲属互助可减轻借贷压力。","蒋澜提到外出人数增加。",
              "蒋澜补充解释梁禾的互助论，亲属可提供无息周转金。"),3,(("explain","switch"),("other","same"))),
    ("shared_word",("词典记录了资本的几种译法。","本表列出了出口总量。","本次资本存量调查只限于国有企业。"),
     3,(("other","unknown"),("other","unknown"))),
    ("open_reference",("收入增加。","工时增加。","他强调其中一项只在旱季成立，未指明是哪一项。"),
     3,(("unclear","unknown"),("unclear","unknown"))),
    ("english",("I find that turnout fell.","I also describe the change of venue.",
                "I restrict my finding on turnout to district elections."),3,(("limit","same"),("other","same"))),
)


def plans(cr,model):
    for name,lines,index,expected in CASES:
        book=SimpleNamespace(snapshot=key(["invented",lines]))
        excerpts=[[[i,line]] for i,line in enumerate(lines,1) if i!=index]
        yield name,expected,[cr.schedule(book,model,"control",lines,index,excerpts,flip) for flip in (False,True)]


def assess(cr,lookup,check):
    counts=Counter(examples=len(CASES),items=2*len(CASES),calls=2*len(CASES))
    results={}
    for name,expected,pair in plans(cr,MODEL):
        readings=[]
        for plan in pair:
            check()
            raw=lookup(plan[0])
            if raw is None:
                break
            rows=cr.decode(plan,MODEL,raw)
            readings.append([plan[0][0],key(raw),rows])
            counts.update(completed=1)
        if len(readings)!=2:
            continue
        results[name]=readings
        for exp,a,b in zip(expected,readings[0][2],readings[1][2],strict=True):
            counts.update(compared=1,order_agrees=int(a==b),role_agrees=int(a[0]==b[0]),
                          voice_agrees=int(a[1]==b[1]),role_correct_both=int(a[0]==b[0]==exp[0]),
                          voice_correct_both=int(a[1]==b[1]==exp[1]),exact=int(tuple(a)==tuple(b)==exp),
                          direct=int(exp[0] not in ("unclear","other")),negative=int(exp[0]=="other"))
            for order,row in (("first",a),("second",b)):
                counts[order+"_role"]+=int(row[0]==exp[0])
                counts[order+"_voice"]+=int(row[1]==exp[1])
                counts[order+"_positive_on_other"]+=int(exp[0]=="other" and row[0] not in ("other","unclear"))
                counts[order+"_miss"]+=int(exp[0] not in ("other","unclear") and row[0] in ("other","unclear"))
    return dict(code=sha(Path(cr.__file__)),model=MODEL,state="diagnostic_only",protocol=cr.VERSION,
                controls=key(CASES),answers=results,counts=dict(counts))


def verify(cr,store,stamp,check):
    report=fetch(store,stamp)
    valid(report==assess(cr,lambda req:store.get(req[0]),check) and
          report["counts"]["completed"]==report["counts"]["calls"] and
          desk.last(BASE/LOG)["checkpoint"]==stamp,"controls_changed")
    return report["counts"]


def run(check,store,batches):
    from catalog.services.retrieval import context_reading as cr
    serial=Reader(check,store,batches)
    def answer(req):
        return serial.ask("context-controls",*req[:4],check,req[4])
    try:
        report=assess(cr,answer,check)
    finally:
        serial.finish()
    stamp=key(report)
    check()
    store.put(stamp,report)
    counts=report["counts"]
    if counts["completed"]==counts["calls"] and desk.last(BASE/LOG).get("checkpoint")!=stamp:
        desk.append(BASE,LOG,dict(state="diagnostic_only",checkpoint=stamp,counts=counts))
    print("controls",stamp,counts,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--batches",type=int,default=0,choices=range(7))
    args=parser.parse_args()
    safe(lambda:guarded("context-controls",lambda check,store:run(check,store,args.batches)))
