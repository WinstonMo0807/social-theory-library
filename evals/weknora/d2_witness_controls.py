"""Paired artificial controls for locating decisive clauses. Keep labels outside both prompts."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_ordered_units import BASE, MODEL, Reader, guarded, key, safe, sha, valid, fetch
from d2_voice_scope import freeze

# Two interpretations per passage. Index zero identifies an absent claim.
# Marks are sufficient substrings of the required speaker or narrowing expression.
PAIRS = (
    (("学者沈舟指出地位竞争会抬高教育支出。", "受访者唐平说自己不曾向亲属借款。"),
     (("地位竞争推高教育支出。",1,"原意相符","被引学者","沈舟",""),
      ("唐平向亲戚借过钱。",2,"明确相反","受访者","唐平",""))),
    (("本文作者认为地方自治会增加协调成本。", "学者顾欣认为只有在征税权下放时地方自治才改变财政分配。"),
     (("地方自治改变财政分配。",2,"部分相符","被引学者","顾欣","征税权下放"),
      ("人口老化导致土地集中。",0,"依据不足",None,"",""))),
    (("学者严一否认人口稠密必然导致犯罪。", "本文作者主张犯罪统计取决于报案制度。"),
     (("人口稠密必然导致犯罪。",1,"明确相反","被引学者","严一",""),
      ("报案制度影响犯罪统计。",2,"原意相符","作者","作者",""))),
    (("受访者何川说他仅在冬季进城做工。", "学者岳安指出季节流动没有削弱族群边界。"),
     (("何川进城做工。",1,"部分相符","受访者","何川","冬季"),
      ("季节流动削弱了族群边界。",2,"明确相反","被引学者","岳安",""))),
    (("本文作者指出这项代际比较只适用于独生子女家庭。", "受访者袁君说祖父曾是木匠。"),
     (("这项代际比较适用于所有家庭。",1,"部分相符","作者","作者","独生子女"),
      ("袁君的父亲在港口做过工。",0,"依据不足",None,"",""))),
    (("学者徐明认为礼仪维系地方秩序。", "受访者程安说集市每周开两次。"),
     (("集市一周开两回。",2,"原意相符","受访者","程安",""),
      ("集市设在教堂外。",0,"依据不足",None,"",""))),
)
PLAN="witness-controls-1.json"


def cases(w):
    from catalog.services.academic_reading import Volume, Page, digest
    for i,(passage,questions) in enumerate(PAIRS):
        for j,(claim,*gold) in enumerate(questions):
            for flip in (False,True):
                lines=list(reversed(passage)) if flip else list(passage)
                text="".join(lines)
                source=dict(work="sample",edition="sample",asset="sample",rev="trial",revision=key(lines),pages=1)
                book=Volume(source,[Page(1,"trial","1",text,digest(text))],[])
                parts={}
                body=[]
                start=0
                for n,line in enumerate(lines,1):
                    ref=book.evidence([(1,start,start+len(line))])
                    parts[str(n)]=(str(n),ref,ref)
                    body.append([str(n),str(n),line])
                    start+=len(line)
                anchor=key(["artificial",lines,claim])
                old,codes=w.review.schedule(book,MODEL,anchor,claim,body)
                new=w.request(book,MODEL,anchor,claim,lines)
                for mode in (("prior","literal") if (i+j+flip)%2 else ("literal","prior")):
                    yield (i,j,flip,mode,old if mode=="prior" else new,book,parts,codes,gold)


def score(w,case,answer):
    i,j,flip,mode,req,book,parts,codes,gold=case
    target,grade,voice,actor,scope=gold
    def ordinal(n):
        return 3-int(n) if flip else int(n)
    def position(k):
        return ordinal(k) if k!="无" else None
    if mode=="prior":
        decoded=w.review.decode(req,codes,MODEL,answer)
        found=sorted(ordinal(k) for k,r in decoded["roles"].items() if r in
                     {"supports","opposes","qualifies","exception","revises"})
        verdict,who=decoded["grade"],decoded["voice"]
        speaker,condition=position(decoded["speaker"]),position(decoded["scope"])
    else:
        decoded=w.decode(req,MODEL,answer)
        located,_,_=w.locate(book,parts,decoded)
        def line(field):
            return next((ordinal(k) for k,(_,ref,_) in parts.items()
                         if ref==located.get("clause") and field in located),None)
        found=[line("clause")] if "clause" in located else []
        speaker,condition=line("actor"),line("scope")
        verdict,who=decoded["判读"],decoded["发言身份"]
    fields=dict(grade=grade==verdict,location=found==([target] if target else []))
    if actor:
        fields.update(voice=who==voice,speaker=speaker==target)
    if scope:
        fields.update(scope=condition==target)
    fields.update(joint=all(fields.values()))
    if mode=="literal":
        if actor:
            fields.update(actor_word=speaker==target and actor in decoded["发言原词"])
        if scope:
            fields.update(scope_word=condition==target and scope in decoded["限定原词"])
    fields["empty_scope"]=not scope and condition is None
    fields["strict"]=all(v for k,v in fields.items() if k!="empty_scope") and (bool(scope) or condition is None)
    return dict(case=[i,j,flip],arm=mode,fields=fields,negative=not target,scope=bool(scope),
                prediction=[verdict,found,who,speaker,condition],input=req[0],answer=key(answer))


def run(check,store,args):
    from catalog.services.retrieval import claim_witness as w
    entries=list(cases(w))
    plan=dict(controls=key(PAIRS),requests=[r[4][0] for r in entries],model=MODEL,
              code=[sha(Path(a)) for a in (__file__,w.__file__,w.review.__file__,w.origin.__file__)],
              artificial=True,mode="diagnostic_only")
    path=BASE/PLAN
    if not args.seal:
        valid(not args.batches and all(store.get(k) is None for k in plan["requests"]),"not_fresh")
        print("seal",freeze(path,plan),"n",len(entries),flush=True)
        return
    valid(path.is_file() and sha(path)==args.seal==freeze(path,plan),"different_controls")
    reader=Reader(check,store,args.batches)
    rows=[]
    try:
        for case in entries:
            check()
            req=case[4]
            raw=reader.ask("witness-controls",*req[:4],check,req[4])
            if raw is None:
                continue
            rows.append(score(w,case,raw))
    finally:
        reader.finish()
    if len(rows)<len(entries):
        print("partial",len(rows))
        return
    check()
    metrics={}
    for arm in ("prior","literal"):
        counts=Counter()
        results={}
        for row in rows:
            if row["arm"]!=arm:
                continue
            for field,ok in row["fields"].items():
                if field=="empty_scope" and row["scope"]:
                    continue
                counts.update({field:int(ok),field+"_n":1})
            results.setdefault(tuple(row["case"][:2]),[]).append(row)
            if row["negative"]:
                counts.update(false_choice=int(bool(row["prediction"][1])))
        valid(len(results)==12 and all(len(a)==2 for a in results.values()),"missing_case")
        counts["stable"]=sum(a["prediction"]==b["prediction"] for a,b in results.values())
        counts["both_joint"]=sum(a["fields"]["joint"] and b["fields"]["joint"] for a,b in results.values())
        metrics[arm]=dict(counts)
    report=dict(plan=args.seal,rows=rows,metrics=metrics,expert_judgment=None)
    stamp=key(report)
    store.put(stamp,report)
    valid(fetch(store,stamp)==report,"changed")
    print("controls",stamp,metrics,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--seal")
    cli.add_argument("--batches",type=int,choices=range(13),default=0)
    args=cli.parse_args()
    safe(lambda:guarded("witness-controls",lambda check,store:run(check,store,args)))
