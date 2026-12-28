"""Separate artificial controls for comparing label and position effects before shelf review."""
from argparse import ArgumentParser
from collections import Counter
from types import SimpleNamespace

from d2_ordered_units import Reader,MODEL,BASE,guarded,safe,key,valid,desk,fetch

LOG="ordered-controls.status.jsonl"
CASES=(
    ("affirm","我认为交换关系能够解释这一差异。","交换关系能够解释这一差异。","supports","原意相符","作者"),
    ("negate","我认为交换关系不能解释这一差异。","交换关系能够解释这一差异。","opposes","明确相反","作者"),
    ("interview","受访者何平说：“工厂从未提供过住房。”","工厂提供过住房。","opposes","明确相反","受访者"),
    ("report","学者陈宁认为制度改变了行动成本。","制度改变了行动成本。","supports","原意相符","被引学者"),
    ("condition","只有在交通便利的地区，交易网络才扩大分工。","交易网络扩大分工。","qualifies","部分相符",None),
    ("no_basis","工程队今年沿江修建了两座码头。","分工必然造成贫困。","unrelated","依据不足",None),
)
DISTRACTOR="附录中列出了三个版本的印刷日期。"
ADDITIONAL=(
    ("self","我主张人口流动扩大了婚姻圈。","人口流动扩大了婚姻圈。","supports","原意相符","作者"),
    ("reversal","我在这里明确否认阶层决定政治偏好。","阶层决定政治偏好。","opposes","明确相反","作者"),
    ("account","受访者林舟答道：“我没有在外地工作过。”","林舟曾在外地工作。","opposes","明确相反","受访者"),
    ("cited","学者方宁写道：“文字使契约更易保存。”","文字使契约更易保存。","supports","原意相符","被引学者"),
    ("limited","仅在灾荒年份，农业工资才会下降。","农业工资会下降。","qualifies","部分相符",None),
    ("missing","档案馆展出了十七世纪的地图。","货币总会削弱亲属关系。","unrelated","依据不足",None),
)
OTHER="第二次印刷调整了目录页的字体。"


def challenge(rv,model,legacy=False):
    for name,focus,claim,role,grade,voice in CASES+(ADDITIONAL if not legacy else ()):
        for second in (False,True):
            for inverse in (False,True):
                lines=[focus,DISTRACTOR if name in {v[0] for v in CASES} else OTHER]
                if second:
                    lines.reverse()
                data=[[str(n),str(n),s] for n,s in enumerate(lines,1)]
                anchor=key(["synthetic","ordered-review-1" if legacy else rv.VERSION,data])
                req,code=rv.schedule(SimpleNamespace(snapshot=anchor),model,anchor,claim,data,
                                     invert=inverse,legacy=legacy)
                yield (name,second,inverse,req,code,role,grade,voice)


def assess(rv,model,lookup,legacy=False):
    trials=[]
    counts=Counter()
    results={}
    for name,second,inverse,req,code,role,grade,voice in challenge(rv,model,legacy):
        counts.update(expected=1)
        raw=lookup(req)
        if raw is None:
            continue
        ans=rv.decode(req,code,model,raw)
        primary="2" if second else "1"
        distractor="1" if second else "2"
        data=dict(role=ans["roles"][primary]==role,unrelated=ans["roles"][distractor]=="unrelated",
                  grade=ans["grade"]==grade)
        if voice:
            data.update(voice=ans["voice"]==voice,speaker=ans["speaker"]==primary)
        if name in ("condition","limited"):
            data.update(scope=ans["scope"]==primary)
        trials.append([req[0],key(raw),name,int(second),int(inverse),data])
        results.setdefault(name,[]).append([ans["roles"][primary],ans["roles"][distractor],ans["grade"]])
        counts.update(complete=1,exact=int(all(data.values())))
        for k,passed in data.items():
            counts.update({k:int(passed),k+"_n":1})
    counts["consistent"]=sum(len(rows)==4 and all(x==rows[0] for x in rows) for rows in results.values())
    return dict(version="ordered-review-1" if legacy else rv.VERSION,model=model,counts=dict(counts),trials=trials,
                rules=key([CASES,DISTRACTOR] if legacy else [CASES,DISTRACTOR,ADDITIONAL,OTHER]),state="diagnostic_only")


def controls(check,store,batches):
    from catalog.services.retrieval import ordered_review as rv
    old=assess(rv,MODEL,lambda req:store.get(req[0]),legacy=True)
    if old["counts"].get("complete")==24:
        valid(old==fetch(store,"4b6166bf187f270713db169719f8541bd8e7413d9c399af458675d5a52945ccf"),"different_baseline")
    reader=Reader(check,store,batches)
    def get(req):
        check()
        return reader.ask("ordered-controls",*req[:4],check,req[4])
    try:
        report=assess(rv,MODEL,get)
    finally:
        reader.finish()
    check()
    digest=key(report)
    store.put(digest,report)
    c=report["counts"]
    check()
    if c.get("complete")==c["expected"] and desk.last(BASE/LOG).get("checkpoint")!=digest:
        desk.append(BASE,LOG,dict(state="diagnostic_only",checkpoint=digest,counts=c))
    print("controls",digest,c,flush=True)


def verify(rv,check,store,stamp):
    def get(req):
        check()
        return store.get(req[0])
    expected=fetch(store,stamp)
    valid(expected==assess(rv,MODEL,get) and expected["counts"]["complete"]==expected["counts"]["expected"]
          and desk.last(BASE/LOG)["checkpoint"]==stamp,"unverified_controls")
    return expected["counts"]


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--batches",type=int,choices=range(13),default=0)
    args=parser.parse_args()
    safe(lambda:guarded("ordered-controls",lambda check,store:controls(check,store,args.batches)))
