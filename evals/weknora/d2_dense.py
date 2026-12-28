"""Diagnose missed neighbours in the two already-opened trials. Never use targets at search time."""
from collections import Counter,defaultdict
import argparse
import json
import math
from pathlib import Path
import time
from unittest.mock import patch

import d2_prefix as driver
from d2_unseen import BASE, ST, valid, sha, key, freeze, protection, desk, TrialGuard
from d2_four import summary
from d2_unseen_score import contains

ROOT=BASE/"dense-control-1"
PROBE=BASE/"dense-go-jmRZ1VZh/probe"
DIGEST="20b52780b0ace747ac59760a13970f070ed28d0cfaf8f47c6baf308b7a03b5fb"
BATCHES={"paired-source-1":"b21342f66a47deaf3caa4ff0bb7129a6e7f65be4c881eeacc1dff745d0858f29",
         "paired-source-2b":"c8c3bb6bfccb34ac06677d8b0818d5da50de0039d6b033695dfe7d0da825b80f"}
MODES=("default","wide","exact")


def locked(path,sig):
    valid(not path.is_symlink() and sha(path)==sig,"receipt")
    return json.loads(path.read_bytes())


def fingerprint(check):
    from d2_unseen import pin
    from d2_focus import pin as later
    folder=ST/"deploy/weknora/keyword"
    valid(sha(PROBE)==DIGEST,"probe changed")
    return key([pin(check),later(check),BATCHES,DIGEST,sha(Path(__file__)),
                *[sha(folder/name) for name in ("dense.go","dense_test.go","dense_overlay.py")]])


def inputs():
    entries={}
    for name,sig in BATCHES.items():
        path=BASE/name
        scores=locked(path/"scores.json",sig)
        result=locked(path/"results.json",scores["results"])
        seal=locked(path/"seal.json",scores["seal"])
        queries=locked(path/"queries.json",seal["questions"])
        valid(len(queries)==24 and set(queries)==set(result["entries"]) and
              result["seal"]==scores["seal"],"incomplete receipts")
        for qid,q in queries.items():
            valid(qid not in entries and qid==key(["trial-2",q]),"duplicate query")
            entries[qid]=(q,result["entries"][qid])
    return entries


def checked_branch(row,mode,limit=100):
    ids=row[mode]
    scores=row[mode+"_scores"]
    valid(len(ids)==len(set(ids))==len(scores)==limit and
          all(math.isfinite(s) and 0<=s<=1.00001 for s in scores) and
          all(a>=b for a,b in zip(scores,scores[1:])) and row[mode+"_us"]>=0,"branch")
    return dict(zip(ids,scores))


def score_overlap(row):
    maps={m:checked_branch(row,m) for m in MODES}
    exact=maps["exact"]
    report={}
    for m in MODES[:-1]:
        data=maps[m]
        common=data.keys()&exact.keys()
        cutoff=min(exact.values())
        report[m]=dict(overlap=len(common),
            missed_above_tie=sum(exact[i]>cutoff+1e-5 for i in exact.keys()-data.keys()),
            max_delta=max((abs(data[i]-exact[i]) for i in common),default=0),
            outside_above_cutoff=sum(data[i]>cutoff+1e-5 for i in data.keys()-exact.keys()))
    return report


def capture(check,monitor):
    prior,g,items,statuses,current=driver.context(check)
    from theory_jobs import Archive
    from edition_probe import vectors
    from matched_shelf import verified
    from django.conf import settings
    from urllib.parse import urlsplit
    valid(urlsplit(settings.DISCOVERY_INFERENCE_URL).hostname in ("localhost","127.0.0.1","::1"),
          "local inference only")
    allowed={i["edition"]:i for i in items}
    program=fingerprint(check)
    entries=inputs()
    handles={q:key(["dense-trace",q,program]) for q in entries}
    with Archive(BASE/"artifacts") as store:
        todo=[(i,k) for i,k in enumerate(sorted(entries)) if store.get(handles[k]) is None]
        for start in range(0,len(todo),4):
            current()
            valid(program==fingerprint(check),"code drift")
            with patch.multiple(driver,PROBE=PROBE,DIGEST=DIGEST),driver.engine(prior,check,monitor) as request:
                for i,qid in todo[start:start+4]:
                    q,(handle,sig)=entries[qid]
                    old=store.get(handle)
                    valid(key(old)==sig and old["query"]==qid,"changed matrix")
                    def run():
                        encoded,tokens=vectors([(qid,q)],g,check)
                        raw=request(Query="vector-control",Allowed=sorted(allowed),
                                    Vector=encoded[qid],Rotation=i%3)
                        comparison=score_overlap(raw)
                        raw["stl"]=old["ids"]["s_dense"]
                        union={d for m in (*MODES,"stl") for d in raw[m]}
                        refs=verified(g,union,statuses,allowed,check)
                        valid(refs.keys()==union and all(refs[d]==old["refs"][d] for d in raw["stl"]),
                              "source drift")
                        return dict(program=program,query=qid,tokens=tokens,vector=key(encoded[qid]),
                                    raw=raw,refs=refs,comparison=comparison,
                                    same_order=raw["default"]==old["ids"]["dense"],
                                    same_set=set(raw["default"])==set(old["ids"]["dense"]))
                    store.step("dense-control",handles[qid],run,current)
                    time.sleep(.35)
            print("verified",len(entries)-len(todo)+min(start+4,len(todo)),flush=True)
        current()
        valid(program==fingerprint(check),"changed")
        manifest={}
        for qid,h in handles.items():
            r=store.get(h)
            valid(r and r["program"]==program and r["query"]==qid,"incomplete")
            manifest[qid]=[h,key(r)]
    print("sealed",freeze(ROOT/"results.json",dict(code=program,entries=manifest)))


def report(check,sig):
    from d2_unseen import shelf
    items,access,current=shelf(check)
    from readonly import g
    from matched_shelf import verified
    from theory_jobs import Archive
    allowed={i["edition"]:i for i in items}
    plan=locked(ROOT/"results.json",sig)
    valid(plan["code"]==fingerprint(check) and set(plan["entries"])==set(inputs()),"drift")
    stats=Counter()
    metrics=defaultdict(list)
    grades={}
    with Archive(BASE/"artifacts") as store:
        for name,stamp in BATCHES.items():
            path=BASE/name
            scores=locked(path/"scores.json",stamp)
            seal=locked(path/"seal.json",scores["seal"])
            origins=locked(path/"origins.json",locked(path/"plan.json",seal["plan"])["answers"])
            pairs=locked(path/"pairs.json",seal["pairs"])
            for mode in ("quote","question"):
                counts=defaultdict(Counter)
                for uid,pair in pairs.items():
                    current()
                    qid=pair[mode]
                    handle,h=plan["entries"][qid]
                    r=store.get(handle)
                    valid(key(r)==h and r["query"]==qid,"changed results")
                    raw=r["raw"]
                    exact=raw["exact"]
                    refs=r["refs"]
                    valid(verified(g,refs.keys(),access,allowed,check)==refs,"changed anchors")
                    stats.update({k:r[k] for k in ("tokens","same_order","same_set")})
                    comp=score_overlap(raw)
                    for m in comp:
                        for k,v in comp[m].items():
                            metrics[m+"_"+k].append(v)
                    for m in MODES:
                        metrics[m+"_ms"].append(raw[m+"_us"]/1000)
                    metrics["stl_overlap"].append(len(set(raw["stl"])&set(exact)))
                    target=origins[uid]["passage"]
                    def rank(m):
                        return next((i for i,d in enumerate(raw[m],1) if contains(refs[d],target)),None)
                    x=rank("exact")
                    for m in (*MODES,"stl"):
                        n=rank(m)
                        counts[m].update(dict(first=n==1,top3=n is not None and n<=3,
                            top20=n is not None and n<=20,any=n is not None,
                            missed=x is not None and n is None,outside=x is None and n is not None))
                grades[name+"_"+mode]=counts
                print(name,mode,{k:dict(v) for k,v in counts.items()},flush=True)
    current()
    amounts={k:dict(summary(v),min=min(v),max=max(v),total=sum(v)) for k,v in metrics.items()}
    print(dict(stats),amounts)
    print("report",freeze(ROOT/"report.json",dict(scores=grades,statistics=stats,metrics=amounts,
                                                  source=sig,human_grades=None)))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--report")
    args=parser.parse_args()
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    with TrialGuard(ROOT,"dense-check" if args.report else "dense-replay") as m:
        def check():
            protection(m.check)
        if args.report:
            report(check,args.report)
        else:
            capture(check,m)


if __name__=="__main__":
    driver.safe(main)
