"""Explain the sealed third run and prepare an independent blind reader queue."""
import argparse
from collections import Counter,defaultdict

from d2_third import ROOT, unused, hits, pin
from d2_unseen import BASE, desk, key, freeze, valid, shelf, TrialGuard, protection
from d2_unseen_score import contains
from d2_dense import locked
from d2_paired_queue import card
from d2_four import summary,blind
from d2_prefix import safe


def trace(row,target,facts):
    valid(hits(row,target)==facts,"inconsistent stages")
    out=Counter()
    for k in ("s_sparse","s_contextual","s_dense","original","patched","native_dense","dense"):
        docs=row["ids"][k]
        rank=next((i for i,d in enumerate(docs,1) if contains(row["refs"][d],target["passage"])),None)
        out[k]=int(rank is not None)
        out[k+"_20"]=int(rank is not None and rank<=20)
    out["wide_gain"]=int(out["dense"] and not out["native_dense"])
    out["wide_loss"]=int(out["native_dense"] and not out["dense"])
    out["D_gain"]=int(facts["D"]["top20"] and not facts["C"]["top20"])
    out["D_loss"]=int(facts["C"]["top20"] and not facts["D"]["top20"])
    out["A_only"]=int(facts["A"]["top20"] and not any(facts[k]["top20"] for k in "BCD"))
    out["D_only"]=int(facts["D"]["top20"] and not any(facts[k]["top20"] for k in "ABC"))
    out["novel"]=len(row["entered"])
    for k,x in facts.items():
        valid((not x["top20"] or x["pool"]) and (not x["pool"] or x["raw"]),"unexplained result")
        out[k+"_lost_before_pool"]=int(x["raw"] and not x["pool"])
        out[k+"_lost_before_20"]=int(x["pool"] and not x["top20"])
    return out


def prepare(check,signature):
    items,access,current=shelf(check)
    from theory_jobs import Archive
    from readonly import g
    from matched_shelf import verified
    allowed={v["edition"]:v for v in items}
    stamps={k:v["revision"] for k,v in allowed.items()}
    excluded,_=unused(check)
    def read(name,sig):
        return locked(ROOT/(name+".json"),sig)
    scores=read("scores",signature)
    result=read("results",scores["results"])
    seal=read("seal",scores["seal"])
    pairs=read("pairs",seal["pairs"])
    queries=read("queries",seal["questions"])
    origins=read("origins",read("plan",seal["plan"])["answers"])
    review=read("review",scores["review"])
    valid(len(pairs)==12 and len(review)==24 and result["seal"]==scores["seal"]
          and seal["code"]==pin(check),"study")
    times=defaultdict(list)
    trace_counts=defaultdict(Counter)
    categories=defaultdict(Counter)
    prompts={}
    queue=[]
    with Archive(BASE/"artifacts") as store:
        for uid,pair in pairs.items():
            current()
            origin=origins[uid]
            valid(origin["line"]["work"] not in excluded,"duplicate work")
            excluded.add(origin["line"]["work"])
            for mode in ("quote","question"):
                qid=pair[mode]
                handle,digest=result["entries"][qid]
                row=store.get(handle)
                valid(key(row)==digest and row["query"]==qid and row["seal"]==scores["seal"]
                      and blind(dict(row,key=qid),scores["results"]) in review,"result")
                ids=set(d for branch in row["ids"].values() for d in branch)
                valid(verified(g,ids,access,allowed,check)=={i:row["refs"][i] for i in ids},"changed")
                facts=scores["details"][uid][mode]
                trace_counts[mode].update(trace(row,origin,facts))
                for k,v in row["times"]["repository_us"].items():
                    times[k].append(v/1000)
                if mode=="question":
                    categories[origin["kind"]].update({k:v["top20"] for k,v in facts.items()})
                    prompts[qid]=queries[qid]
                    queue.append(card(row,qid,scores["results"],stamps))
    current()
    ids=[v["id"] for r in queue for v in r["candidates"]]
    valid(len(prompts)==len(queue)==12 and len(ids)==len(set(ids)),"duplicate")
    packet=dict(scope=stamps,prompts=prompts,items=sorted(queue,key=lambda x:x["assessment"]))
    stamp=freeze(BASE/"paired-review-3.json",packet)
    report=dict(study=signature,review=stamp,candidates=len(ids),trace=trace_counts,categories=categories,
                repository={k:summary(v) for k,v in times.items()})
    print("review",freeze(ROOT/"trace.json",report),report)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("scores")
    args=cli.parse_args()
    desk.verify_directory(ROOT)
    with TrialGuard(ROOT,"third-review") as m:
        prepare(lambda:protection(m.check),args.scores)


if __name__=="__main__":
    safe(main)
