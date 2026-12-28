"""Factorial diagnosis of explicit speaker and restriction fields. Synthetic controls only."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_inquiry import ROOT,MODEL,Reader,key,guarded,safe,sha,locked,freeze,valid,desk,protocol


def samples(check):
    from catalog.services.academic_reading import Page,Volume,digest
    from catalog.services.retrieval import chapter_inquiry as iq,chapter_dialogue as cd
    # No comma splits, one reference per code. No author name or catalog title in the input.
    for named in (False,True):
        for limited in (False,True):
            for reverse in (False,True):
                claim = ("学者齐澄提出" if named else "")+"分组计票使社团的少数意见更可见。"
                filler = "该社团名册按姓氏笔画排序。"
                other = ("上述分组计票的判断仅适用于逐组公开票数的社团。" if limited
                         else "档案员把社团名册移入东侧书架。")
                texts = [filler,claim,other] if reverse else [claim,filler,other]
                pages = [Page(i,str(i),str(i),v,digest(v)) for i,v in enumerate(texts,1)]
                book = Volume(dict(work="fixture",edition="control",asset="3"*32,revision="fixture",
                                   rev="4"*32,pages=len(pages)),pages,[])
                lines = []
                for i,t in enumerate(texts,1):
                    ref = book.evidence([[i,0,len(t)]])
                    row = iq.focus.cr.Line(ref,(i-1,),(),(),0)
                    lines.append(cd.Passage("same",0,row,"语境",(),None,None))
                w = iq.ClauseRange(book,lines,check)
                q = iq.Probe(key(texts),key([texts,"control"]),"分组计票对社团少数意见有什么作用？",
                             (0,1),(0,1),(2,),1,0,"empty")
                yield w,q,dict(lead="2" if reverse else "1",name="齐澄" if named else "",
                               limit="3" if limited else "无",reverse=reverse)


def run(check,store,args):
    desk.verify_directory(ROOT)
    cases = list(samples(check))
    plan = dict(code=sha(Path(__file__)),protocol=protocol(),synthetic=True,
                inputs=[[w.request(q,MODEL)[0],gold] for w,q,gold in cases])
    if not args.plan:
        valid(not args.batches,"seal")
        print("control",freeze(ROOT/"control.json",plan),flush=True)
        return
    valid(plan==locked(ROOT/"control.json",args.plan),"changed_control")
    reader = Reader(check,store,args.batches)
    stats,records = Counter(),[]
    try:
        for w,q,gold in cases:
            req = w.request(q,MODEL)
            v = reader.ask("inquiry-control",*req[:4],check,req[4])
            if v is None:
                print("pending",8-len(records),flush=True)
                return
            bound = w.bind(q,MODEL,v)
            raw = v["reply"]
            name = raw["称谓"].strip()
            supported = raw["主据"]==gold["lead"]
            limitation = raw["限定"]==gold["limit"]
            extra = sum(raw[k]!="无" for k in ("补据","异议","例子","修正"))
            exact = supported and limitation and name==gold["name"] and not extra
            candidate = bound["status"]=="candidate"
            records.append([req[0],key(v),key(bound),exact])
            stats.update(cases=1,lead=int(supported),limit=int(limitation),
                         explicit_name=int(bool(gold["name"]) and name==gold["name"]),
                         correctly_empty=int(not gold["name"] and not name),
                         limited_hit=int(gold["limit"]=="3" and limitation),
                         false_limit=int(gold["limit"]=="无" and not limitation),
                         extra=int(extra>0),exact_fields=int(exact),candidate=int(candidate),
                         candidate_with_errors=int(candidate and not exact))
    finally:
        reader.finish()
    check()
    valid(len(records)==8,"coverage")
    receipt=dict(plan=args.plan,results=records,counts=dict(stats),synthetic=True)
    print("diagnostic",freeze(ROOT/"control-results.json",receipt),dict(stats))


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("plan",nargs="?")
    parser.add_argument("--batches",type=int,choices=range(3),default=0)
    args=parser.parse_args()
    safe(lambda:guarded("inquiry-control",lambda check,store:run(check,store,args)))
