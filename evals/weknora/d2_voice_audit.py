"""Reconcile sealed replies with serial call logs. No raw text, ratings, or inference."""
from argparse import ArgumentParser
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path

from d2_voice_control import protection
from d2_voice_inputs import PRIOR
from d2_work import BASE, desk, TrialGuard

PILOT="4e5ee2fe81f67c02ffd6a3b56c48a4d3814da90aed6c600340beb731f8642ea2"
ABLATION="5535f2f2b2bd9d519725fc0e9540c3686244d4af2ddf77f6d9b680b3ae7ecae3"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def metrics(rows):
    latencies=sorted(r["ms"] for r in rows)
    return dict(calls=len(rows),prompt=sum(r["prompt"] for r in rows),
                generated=sum(r["generated"] for r in rows),ms=sum(latencies),
                p50=latencies[ceil(.50*len(rows))-1],p95=latencies[ceil(.95*len(rows))-1])


def match(events, usage, expected, model):
    """Refuse to attribute calls when time ranges overlap or any observation is missing."""
    started={}
    saved=[]
    previous=None
    for event in events:
        key=event["key"]
        if key not in expected or event["status"] not in {"started","saved","failed"}:
            continue
        at=datetime.fromisoformat(event["at"]).timestamp()
        require(event["job"]==expected[key][0],"wrong job")
        if event["status"]=="started":
            require(key not in started and previous is None,"duplicate or concurrent generation")
            previous=key
            started[key]=at
        else:
            require(event["status"]=="saved" and key==previous and
                    event["digest"]==expected[key][2] and at>=started[key],"unbound result")
            saved.append((key,at))
            previous=None
    require(saved and previous is None and len(saved)==len(expected),"missing result")
    window=[u for u in usage if started[saved[0][0]]<=u["at"]<saved[-1][1]+1]
    require(len(window)==len(saved),"ambiguous usage")
    by_arm=defaultdict(list)
    for (key,end),u in zip(saved,window,strict=True):
        require(u["model"]==model and u["complete"] is True and u["stop"]=="stop" and
                started[key]<=u["at"]<end+1 and u["at"]-u["ms"]/1000>=started[key]-.1,
                "inconsistent model or timing")
        by_arm[expected[key][1]].append(u)
    return dict(total=metrics(window),groups={name:metrics(rows) for name,rows in by_arm.items()},
                elapsed_window_s=int(saved[-1][1]-started[saved[0][0]]))


def audit(validation,check):
    from readonly import g
    from catalog.services.academic_reading import digest
    import context_desk as ctx
    import voice_review as review
    scope=ctx.artifact
    control=scope(PRIOR)
    model=scope(control["seal"])["model"]
    expected={}
    def add(job,arm,key,stamp):
        if len(expected)%4==0:
            check()
        require(key not in expected and digest(scope(key,stamp))==stamp,"bad binding")
        expected[key]=(job,arm,stamp)
    for key,stamp in control["replies"]:
        add("artificial-voice","opened",key,stamp)
    for row in scope(ABLATION)["outputs"]:
        if row["arm"]=="baseline":
            require(expected[row["key"]][2]==row["reply"],"missing reused control")
        else:
            add("voice-input","opened-"+row["arm"],row["key"],row["reply"])
    pilot=scope(PILOT)
    full=scope(review.REPORT)
    plan=scope(full["plan"])
    require(full["pending"]==0 and len(full["samples"])==58 and len(pilot["samples"])==4 and
            plan["model"]["model"]==model and full["plan"]==review.PLAN and
            plan==dict(scope(pilot["plan"]),model=plan["model"]),"changed selection")
    for i,entry in enumerate(full["samples"]):
        record=scope(entry)
        require(record["edition"]==plan["samples"][i]["edition"] and
                record["plan"]==review.PLAN and record["submitted"] is False,"wrong record")
        add("source-voice-options","real-options",record["input"],record["reply"])
        if i<4:
            old=scope(pilot["samples"][i])
            require(old["proof"]==record["proof"],"changed proof")
            add("source-voice","real-pilot",old["input"],old["reply"])
    holdout=scope(validation)
    require(holdout["pending"]==0 and len(holdout["results"])==24 and
            scope(holdout["plan"])["model"]==model,"missing validation")
    for row in holdout["results"]:
        add("voice-validation","new-"+row["arm"],row["key"],row["output"])
    def read(path):
        require(ctx.private(path) and not path.stat().st_mode&0o077,"insecure log")
        with path.open() as f:
            for line in f:
                yield json.loads(line)
    check()
    result=match(read(BASE/"artifacts/jobs.jsonl"),read(BASE/"model.jsonl"),expected,model)
    check()
    return dict(result,model=model,inputs=[PRIOR,ABLATION,PILOT,review.REPORT,validation],
                code=sha256(Path(__file__).read_bytes()).hexdigest(),human_grade=None,migration_net=None)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--validation",required=True)
    args=parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"voice-accounting") as monitor:
        report=audit(args.validation,lambda:protection(monitor.check))
    data=json.dumps(report,sort_keys=True).encode()
    stamp=sha256(data).hexdigest()
    path=BASE/("voice-accounting-"+stamp+".json")
    if path.exists():
        require(not path.is_symlink() and path.read_bytes()==data,"changed accounting")
    else:
        with path.open("xb") as f:
            f.write(data)
    print(stamp,report["total"],report["groups"])
