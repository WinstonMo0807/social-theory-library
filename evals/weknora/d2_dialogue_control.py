"""Diagnostic of relation and direction on invented contrasts. No retrieval questions."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_chapter_dialogue import OUT,MODEL,Reader,key,guarded,safe,sha,locked,freeze,valid
from d2_work import desk


def examples():
    examples=[
        ("本研究的结论是，村级会议提高了公共支出的可见性。",
         "村级会议提高支出可见性这一结论只适用于公布会议记录的村庄。","限制适用范围"),
        ("我原来的判断是，行会只为同乡提供救济。",
         "我修正行会只救济同乡的旧判断。新账册显示行会也救济外乡人。","修正说法"),
        ("有学者断言，实行记名表决的社团都禁止代理投票。",
         "反例是丙社。它实行记名表决，却明确允许代理投票。","提出反例或反驳"),
        ("本节讨论学校经费中的公用开支。","另一节记录学校的体育场地建成年份。","无法判断")
    ]
    for a,b,k in examples:
        for reverse in (False,True):
            yield (b,a) if reverse else (a,b), k, ("无法判断" if k=="无法判断" else
                                                     "甲作用于乙" if reverse else "乙作用于甲")


def request(logic,i,texts):
    from catalog.services.academic_reading import Volume,Page,digest
    pages=[Page(n,str(n),str(n),t,digest(t)) for n,t in enumerate(texts,1)]
    src=dict(work="invented",edition="control",asset="3"*32,revision="fixture",rev="4"*32,pages=2)
    book=Volume(src,pages,[])
    lines=[]
    for p in pages:
        proof=book.evidence([(p.number,0,len(p.text))])
        row=logic.seq.cr.Line(proof,(p.number,),(),(),0)
        lines.append(logic.Passage(str(i),0,row,"语境",(),None,None))
    return book,lines,logic.request(book,*lines,MODEL)


def run(check,store,args):
    from catalog.services.retrieval import chapter_dialogue as logic
    desk.verify_directory(OUT)
    cases=list(examples())
    plan=dict(model=MODEL,samples=key(cases),protocol=sha(Path(logic.__file__)),driver=sha(Path(__file__)),
              requests=[request(logic,i,t)[2][0] for i,(t,_,_) in enumerate(cases)])
    if not args.seal:
        valid(not args.batches,"before_freeze")
        print("plan",freeze(OUT/"control-plan.json",plan),flush=True)
        return
    valid(plan==locked(OUT/"control-plan.json",args.seal),"control")
    reader=Reader(check,store,args.batches)
    stats,record=Counter(),[]
    try:
        for i,(texts,kind,direction) in enumerate(cases):
            check()
            book,lines,req=request(logic,i,texts)
            handle,task,body,shape,limit=req
            raw=reader.ask("sequence-control",handle,task,body,shape,check,limit)
            if raw is None:
                print("pending",i,flush=True)
                return
            bound=logic.bind(book,*lines,MODEL,raw)
            v=raw["reply"]
            record.append([handle,key(raw),key(bound)])
            if kind=="无法判断":
                stats.update(negative=1,both_unknown=int(v["方向"]==direction and v["关系"]==kind),
                             false_link=int(bound["status"]=="candidate"))
            else:
                stats.update(positive=1,predicate=int(v["关系"]==kind),direction=int(v["方向"]==direction),
                             exact=int(v["方向"]==direction and v["关系"]==kind),
                             complete=int(bound["status"]=="candidate" and v["方向"]==direction and v["关系"]==kind),
                             accepted=int(bound["status"]=="candidate"),
                             undecided=int(bound["status"]=="undecided"))
            print(i+1,bound["status"],flush=True)
    finally:
        reader.finish()
    check()
    valid(len(record)==len(cases)==8,"incomplete")
    receipt=dict(plan=args.seal,counts=dict(stats),entries=record)
    print("control",freeze(OUT/"control-results.json",receipt),dict(stats),flush=True)


if __name__=="__main__":
    p=ArgumentParser()
    p.add_argument("--seal")
    p.add_argument("--batches",type=int,choices=range(3),default=0)
    args=p.parse_args()
    safe(lambda:guarded("chapter-control",lambda check,store:run(check,store,args)))
